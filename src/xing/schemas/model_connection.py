"""模型连接 API 的请求/响应模型。

密钥永远不进入响应模型；编辑时 ``api_key`` 不传表示保留原密钥。
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

Capability = Literal["CHAT", "EMBEDDING"]


def _default_capabilities() -> list[Capability]:
    return ["CHAT"]


class ProviderPresetOut(BaseModel):
    key: str
    label: str
    base_url: str | None
    requires_base_url: bool = False


class ModelConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    provider: str = Field(min_length=1, max_length=40)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str = Field(min_length=1, max_length=4096)
    capabilities: list[Capability] = Field(default_factory=_default_capabilities)
    chat_model: str | None = Field(default=None, max_length=200)
    embedding_model: str | None = Field(default=None, max_length=200)
    fast_model: str | None = Field(default=None, max_length=200)
    smart_model: str | None = Field(default=None, max_length=200)
    embedding_dim: int | None = 1024
    input_price_per_1k: Decimal = Field(default=Decimal("0"), ge=0)
    output_price_per_1k: Decimal = Field(default=Decimal("0"), ge=0)
    max_output_tokens: int = Field(default=8192, ge=1, le=1_000_000)
    is_default: bool = False

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("连接名称不能为空")
        return value

    @field_validator("capabilities")
    @classmethod
    def _unique_caps(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class ModelConnectionUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    provider: str | None = Field(default=None, min_length=1, max_length=40)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, min_length=1, max_length=4096)
    capabilities: list[Capability] | None = None
    chat_model: str | None = Field(default=None, max_length=200)
    embedding_model: str | None = Field(default=None, max_length=200)
    fast_model: str | None = Field(default=None, max_length=200)
    smart_model: str | None = Field(default=None, max_length=200)
    embedding_dim: int | None = None
    input_price_per_1k: Decimal | None = Field(default=None, ge=0)
    output_price_per_1k: Decimal | None = Field(default=None, ge=0)
    max_output_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    is_default: bool | None = None
    status: Literal["ACTIVE", "DISABLED"] | None = None

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("连接名称不能为空")
        return value


class ModelConnectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    owner_type: str
    workspace_id: UUID | None
    name: str
    provider: str
    base_url: str
    key_last4: str
    has_api_key: bool = True
    capabilities: list[str]
    chat_model: str | None
    embedding_model: str | None
    fast_model: str | None
    smart_model: str | None
    embedding_dim: int | None
    input_price_per_1k: Decimal
    output_price_per_1k: Decimal
    max_output_tokens: int
    is_default: bool
    status: str
    last_tested_at: datetime | None
    last_test_ok: bool | None
    last_test_error: str | None
    created_at: datetime
    updated_at: datetime


class ModelConnectionTestRequest(BaseModel):
    capability: Capability | None = None
    model: str | None = Field(default=None, max_length=200)


class ModelConnectionCheckOut(BaseModel):
    capability: str
    model: str
    ok: bool
    latency_ms: int
    error_code: str | None = None
    message: str | None = None


class ModelConnectionTestOut(BaseModel):
    ok: bool
    checks: list[ModelConnectionCheckOut]
    error_code: str | None = None
    message: str | None = None


class WorkspaceModelSettingsOut(BaseModel):
    workspace_id: UUID
    embedding_connection_id: UUID | None
    embedding_model: str | None
    embedding_dim: int | None
    updated_at: datetime | None


class WorkspaceModelSettingsUpdate(BaseModel):
    embedding_connection_id: UUID | None = None
    embedding_model: str | None = Field(default=None, max_length=200)


__all__ = [
    "Capability",
    "ModelConnectionCheckOut",
    "ModelConnectionCreate",
    "ModelConnectionOut",
    "ModelConnectionTestOut",
    "ModelConnectionTestRequest",
    "ModelConnectionUpdate",
    "ProviderPresetOut",
    "WorkspaceModelSettingsOut",
    "WorkspaceModelSettingsUpdate",
]
