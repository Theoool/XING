"""把一次 Agent run 解析成具体的 provider / model / 价格。"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.agents import routing
from xing.agents.pricing import ModelPrice
from xing.agents.provider import (
    EmbeddingProvider,
    LlmProvider,
    OpenAIProvider,
    get_embedder,
    get_provider,
)
from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.core.model_secrets import decrypt_secret
from xing.models.model_connection import ModelConnection, WorkspaceModelSetting
from xing.models.runtime import AgentRun

log = structlog.get_logger(__name__)


class ModelResolutionError(NonRetryableError):
    code = "MODEL_RESOLUTION_ERROR"


@dataclass(frozen=True, slots=True)
class ResolvedChat:
    provider: LlmProvider
    model: str
    fast_model: str
    smart_model: str
    price: ModelPrice | None
    billing_mode: str
    connection_id: UUID | None
    provider_ref: str

    def model_for(self, purpose: str, *, escalate: int = 0) -> str:
        tier = routing.tier_for(purpose, escalate=escalate)
        return self.fast_model if tier == routing.FAST else self.smart_model

    def downgrade(self, model: str) -> str | None:
        if model != self.smart_model or self.fast_model == self.smart_model:
            return None
        return self.fast_model


@dataclass(frozen=True, slots=True)
class ResolvedEmbedding:
    provider: EmbeddingProvider
    model: str
    dimensions: int
    price: ModelPrice | None
    billing_mode: str
    connection_id: UUID | None
    provider_ref: str


def _connection_aad(connection: ModelConnection) -> str:
    owner_id = connection.owner_user_id or connection.workspace_id
    assert owner_id is not None
    return f"model_connection:{connection.owner_type}:{owner_id}:{connection.id}"


def _price_of(connection: ModelConnection) -> ModelPrice:
    return ModelPrice(
        input_per_1k=Decimal(connection.input_price_per_1k or 0),
        output_per_1k=Decimal(connection.output_price_per_1k or 0),
        max_output_tokens=int(connection.max_output_tokens or 8192),
    )


def _provider_of(connection: ModelConnection) -> OpenAIProvider:
    try:
        key = decrypt_secret(connection.api_key_ciphertext, aad=_connection_aad(connection))
    except RuntimeError as exc:
        raise ModelResolutionError(
            f"模型连接 {connection.name} 的 API Key 无法解密，请重新填写",
            code="MODEL_KEY_DECRYPT_FAILED",
        ) from exc
    # ``enable_thinking`` 是 qwen 系私有参数。发给 OpenAI/DeepSeek 等
    # 兼容端点会被当成未知字段拒绝，所以只对 DashScope 透传。
    thinking = settings.llm_enable_thinking if connection.provider == "dashscope" else None
    return OpenAIProvider(
        api_key=key,
        base_url=connection.base_url,
        enable_thinking=thinking,
    )


def _resolved_chat(connection: ModelConnection) -> ResolvedChat:
    if connection.status != "ACTIVE" or "CHAT" not in (connection.capabilities or []):
        raise ModelResolutionError(
            f"模型连接 {connection.name} 当前不可用于 Chat", code="MODEL_CONNECTION_UNAVAILABLE"
        )
    if not connection.chat_model:
        raise ModelResolutionError(
            f"模型连接 {connection.name} 没有配置 Chat 模型", code="CHAT_MODEL_MISSING"
        )
    return ResolvedChat(
        provider=_provider_of(connection),
        model=connection.chat_model,
        fast_model=connection.fast_model or connection.chat_model,
        smart_model=connection.smart_model or connection.chat_model,
        price=_price_of(connection),
        billing_mode="BYOK",
        connection_id=connection.id,
        provider_ref=f"{connection.provider}:{connection.id}",
    )


def _resolved_embedding(connection: ModelConnection) -> ResolvedEmbedding:
    if connection.status != "ACTIVE" or "EMBEDDING" not in (connection.capabilities or []):
        raise ModelResolutionError(
            f"模型连接 {connection.name} 当前不可用于 Embedding",
            code="MODEL_CONNECTION_UNAVAILABLE",
        )
    if not connection.embedding_model:
        raise ModelResolutionError(
            f"模型连接 {connection.name} 没有配置 Embedding 模型",
            code="EMBEDDING_MODEL_MISSING",
        )
    dimensions = connection.embedding_dim or settings.embedding_dim
    if dimensions != 1024:
        raise ModelResolutionError(
            "Embedding 维度必须是 1024", code="EMBEDDING_DIM_UNSUPPORTED"
        )
    return ResolvedEmbedding(
        provider=_provider_of(connection),
        model=connection.embedding_model,
        dimensions=dimensions,
        price=_price_of(connection),
        billing_mode="BYOK",
        connection_id=connection.id,
        provider_ref=f"{connection.provider}:{connection.id}",
    )


def _platform_chat() -> ResolvedChat:
    provider = get_provider()
    return ResolvedChat(
        provider=provider,
        model=settings.llm_model,
        fast_model=routing.fast_model(),
        smart_model=routing.smart_model(),
        price=None,
        billing_mode="PLATFORM",
        connection_id=None,
        provider_ref=provider.name,
    )


def _platform_embedding() -> ResolvedEmbedding:
    provider = get_embedder()
    return ResolvedEmbedding(
        provider=provider,
        model=settings.embedding_model,
        dimensions=settings.embedding_dim,
        price=None,
        billing_mode="PLATFORM",
        connection_id=None,
        provider_ref=provider.name,
    )


def _can_use(connection: ModelConnection, run: AgentRun) -> bool:
    if connection.owner_type == "USER":
        return bool(run.created_by and connection.owner_user_id == run.created_by)
    return connection.workspace_id == run.workspace_id


async def _default_connection(
    session: AsyncSession, *, owner_type: str, owner_id: UUID, capability: str
) -> ModelConnection | None:
    if owner_type == "USER":
        stmt = select(ModelConnection).where(
            ModelConnection.owner_type == "USER",
            ModelConnection.owner_user_id == owner_id,
            ModelConnection.is_default.is_(True),
            ModelConnection.status == "ACTIVE",
        )
    else:
        stmt = select(ModelConnection).where(
            ModelConnection.owner_type == "WORKSPACE",
            ModelConnection.workspace_id == owner_id,
            ModelConnection.is_default.is_(True),
            ModelConnection.status == "ACTIVE",
        )
    rows = (await session.execute(stmt)).scalars().all()
    return next((row for row in rows if capability in (row.capabilities or [])), None)


async def resolve_chat(session: AsyncSession, run: AgentRun) -> ResolvedChat:
    if not settings.model_connections_enabled:
        return _platform_chat()

    if run.model_connection_id:
        connection = await session.get(ModelConnection, run.model_connection_id)
        if connection is not None and _can_use(connection, run):
            return _resolved_chat(connection)

    if run.created_by:
        connection = await _default_connection(
            session, owner_type="USER", owner_id=run.created_by, capability="CHAT"
        )
        if connection is not None:
            return _resolved_chat(connection)

    connection = await _default_connection(
        session, owner_type="WORKSPACE", owner_id=run.workspace_id, capability="CHAT"
    )
    if connection is not None:
        return _resolved_chat(connection)

    return _platform_chat()


async def resolve_embedding(session: AsyncSession, *, workspace_id: UUID) -> ResolvedEmbedding:
    if not settings.model_connections_enabled:
        return _platform_embedding()

    setting = await session.get(WorkspaceModelSetting, workspace_id)
    if setting and setting.embedding_connection_id:
        connection = await session.get(ModelConnection, setting.embedding_connection_id)
        if (
            connection is not None
            and connection.owner_type == "WORKSPACE"
            and connection.workspace_id == workspace_id
        ):
            return _resolved_embedding(connection)

    connection = await _default_connection(
        session, owner_type="WORKSPACE", owner_id=workspace_id, capability="EMBEDDING"
    )
    if connection is not None:
        return _resolved_embedding(connection)

    return _platform_embedding()


__all__ = [
    "ModelResolutionError",
    "ResolvedChat",
    "ResolvedEmbedding",
    "resolve_chat",
    "resolve_embedding",
]
