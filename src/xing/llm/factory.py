"""模型工厂：**唯一**允许实例化模型客户端的地方（规范 §1.5 / §5）。

一次调用要过的三步都在这里：

    resolve_model(session, ...)  →  ModelSpec   （BYOK 连接 / 平台默认，含价格与计费方）
    chat_model(spec, purpose=...) →  ChatModel  （按用途选档位，建出 ChatOpenAI 或 stub）
    chat.metadata()               →  账本回调要的全部字段（模型、价格、计费方、连接）

为什么解析逻辑不复用 ``agents/model_resolver.py``：``xing.llm`` 不许 import
``xing.agents``（过渡期只留 ``agents.pricing``）。旧解析器在 G1 随旧运行时时
一起删除，届时这里就是唯一实现。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import cast
from uuid import UUID

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from xing.agents.pricing import ModelPrice, UnknownModel, price_of
from xing.core.config import settings
from xing.core.errors import NonRetryableError
from xing.core.model_secrets import decrypt_secret
from xing.llm.capabilities import TEXT
from xing.llm.stub import StubChatModel
from xing.models.model_connection import ModelConnection
from xing.models.runtime import LlmPurpose

#: 档位。与 ``agents/routing.py`` 同一张表（G1 之后只剩这一份）。
FAST = "fast"
SMART = "smart"
_TIERS: tuple[str, ...] = (FAST, SMART)

#: 用途 → 档位。未列入的一律 smart：新用途宁可多花钱，也不要在没人验证过的
#: 情况下悄悄降级。REPAIR 必须比写坏它的那档更聪明，所以也归 smart。
PURPOSE_TIERS: dict[str, str] = {
    LlmPurpose.PLAN: SMART,
    LlmPurpose.GENERATE: SMART,
    LlmPurpose.REPAIR: SMART,
    LlmPurpose.ANALYZE: FAST,
    LlmPurpose.SELF_CHECK: FAST,
    LlmPurpose.TOOL_DECISION: FAST,
}


class ModelResolutionError(NonRetryableError):
    """模型连接不可用 / Key 解不开 / 没配模型。重试不会变好，直接终态。"""

    code = "MODEL_RESOLUTION_ERROR"


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """一次模型解析的结果。纯值，不含会话与连接对象。"""

    provider: str
    base_url: str
    api_key: str
    fast_model: str
    smart_model: str
    #: BYOK 连接自带价格；平台默认走全局价格表，所以这里是 None。
    price: ModelPrice | None = None
    billing_mode: str = "PLATFORM"
    connection_id: UUID | None = None
    enable_thinking: bool | None = None
    max_output_tokens: int | None = None

    def model_for(self, purpose: str, *, escalate: int = 0) -> str:
        """用途 + 升级档 → 具体模型名。``escalate`` 往上走，到顶就停在最贵那档。"""
        tier = PURPOSE_TIERS.get(purpose, SMART)
        index = _TIERS.index(tier) + max(0, escalate)
        return self.fast_model if _TIERS[min(index, len(_TIERS) - 1)] == FAST else self.smart_model

    def price_for(self, model: str) -> ModelPrice | None:
        if self.price is not None:
            return self.price
        try:
            return price_of(model)
        except UnknownModel:
            return None


@dataclass(frozen=True, slots=True)
class ChatModel:
    """一次模型调用的句柄：基座模型 + 这次调用的账本元数据。

    节点只该通过 ``runtime.context.model(purpose)`` 拿它。``metadata()`` 里的
    ``xing_*`` 字段是 ``LedgerCallback`` 记账的唯一来源 —— 少写一个字段，
    ``llm_calls`` 那一行就会缺一列。
    """

    llm: BaseChatModel
    purpose: str
    provider: str
    model: str
    price: ModelPrice | None
    billing_mode: str
    connection_id: UUID | None = None
    prompt_id: str | None = None
    prompt_version: str | None = None

    def metadata(self, extra: Mapping[str, object] | None = None) -> dict[str, object]:
        meta: dict[str, object] = {
            "xing_purpose": self.purpose,
            "xing_provider": self.provider,
            "xing_model": self.model,
            "xing_billing_mode": self.billing_mode,
            "xing_connection_id": str(self.connection_id) if self.connection_id else None,
            # 非结构化调用（裸 ainvoke）的档位就是 text；structured() 会把它改写
            # 成实际命中的档位（json_schema / function_calling / json_mode）。
            "xing_output_mode": TEXT,
        }
        if self.price is not None:
            meta["xing_price_input"] = str(self.price.input_per_1k)
            meta["xing_price_output"] = str(self.price.output_per_1k)
            meta["xing_price_max_output"] = str(self.price.max_output_tokens)
        if self.prompt_id is not None:
            meta["xing_prompt_id"] = self.prompt_id
        if self.prompt_version is not None:
            meta["xing_prompt_version"] = self.prompt_version
        if extra:
            meta.update(extra)
        return meta

    def config(self, extra: Mapping[str, object] | None = None) -> RunnableConfig:
        """直接调 ``chat.llm.ainvoke(...)`` 时传给 config（非结构化路径用）。"""
        config: dict[str, object] = {"metadata": self.metadata(extra), "tags": [self.purpose]}
        return cast(RunnableConfig, config)


async def resolve_model(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID | None = None,
    connection_id: UUID | None = None,
) -> ModelSpec:
    """按「显式连接 → 用户默认 → 工作区默认 → 平台默认」解析这次用哪个模型。"""
    if settings.model_connections_enabled:
        connection = await _pick_connection(
            session,
            workspace_id=workspace_id,
            user_id=user_id,
            connection_id=connection_id,
        )
        if connection is not None:
            return _spec_from_connection(connection)
    return platform_spec()


async def _pick_connection(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID | None,
    connection_id: UUID | None,
) -> ModelConnection | None:
    if connection_id is not None:
        pinned = await session.get(ModelConnection, connection_id)
        if pinned is not None and _usable_for(pinned, workspace_id, user_id):
            return pinned
    if user_id is not None:
        personal = await _default_connection(
            session, owner_type="USER", owner_id=user_id, capability="CHAT"
        )
        if personal is not None:
            return personal
    return await _default_connection(
        session, owner_type="WORKSPACE", owner_id=workspace_id, capability="CHAT"
    )


def _usable_for(connection: ModelConnection, workspace_id: UUID, user_id: UUID | None) -> bool:
    """连接必须属于本次运行的租户：个人连接只认本人，工作区连接只认本空间。"""
    if connection.owner_type == "USER":
        return user_id is not None and connection.owner_user_id == user_id
    return connection.workspace_id == workspace_id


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


def _spec_from_connection(connection: ModelConnection) -> ModelSpec:
    if connection.status != "ACTIVE" or "CHAT" not in (connection.capabilities or []):
        raise ModelResolutionError(
            f"模型连接 {connection.name} 当前不可用于 Chat",
            code="MODEL_CONNECTION_UNAVAILABLE",
        )
    if not connection.chat_model:
        raise ModelResolutionError(
            f"模型连接 {connection.name} 没有配置 Chat 模型", code="CHAT_MODEL_MISSING"
        )
    owner_id = connection.owner_user_id or connection.workspace_id
    aad = f"model_connection:{connection.owner_type}:{owner_id}:{connection.id}"
    try:
        key = decrypt_secret(connection.api_key_ciphertext, aad=aad)
    except RuntimeError as exc:
        raise ModelResolutionError(
            f"模型连接 {connection.name} 的 API Key 无法解密，请重新填写",
            code="MODEL_KEY_DECRYPT_FAILED",
        ) from exc
    # ``enable_thinking`` 是 qwen 系私有参数：发给别的网关会被当未知字段拒绝。
    thinking = settings.llm_enable_thinking if connection.provider == "dashscope" else None
    return ModelSpec(
        provider=connection.provider,
        base_url=connection.base_url,
        api_key=key,
        fast_model=connection.fast_model or connection.chat_model,
        smart_model=connection.smart_model or connection.chat_model,
        price=ModelPrice(
            input_per_1k=Decimal(connection.input_price_per_1k or 0),
            output_per_1k=Decimal(connection.output_price_per_1k or 0),
            max_output_tokens=int(connection.max_output_tokens or 8192),
        ),
        billing_mode="BYOK",
        connection_id=connection.id,
        enable_thinking=thinking,
        max_output_tokens=int(connection.max_output_tokens or 8192),
    )


def platform_spec() -> ModelSpec:
    """平台默认模型（settings.llm_*）。没有 BYOK 连接时用它。"""
    provider = (settings.llm_provider or "stub").strip().lower()
    if provider == "stub":
        smart = settings.llm_model or "stub-1"
        fast = settings.llm_model_fast or smart
        return ModelSpec(
            provider="stub",
            base_url="",
            api_key="",
            fast_model=fast,
            smart_model=settings.llm_model_smart or smart,
            max_output_tokens=settings.llm_max_output_tokens,
        )
    if provider == "openai":
        if not settings.openai_api_key:
            raise ModelResolutionError(
                "LLM_PROVIDER=openai 但没有配置 OPENAI_API_KEY", code="MODEL_RESOLUTION_ERROR"
            )
        smart = settings.llm_model_smart or settings.llm_model
        return ModelSpec(
            provider="openai",
            base_url=settings.openai_base_url,
            api_key=settings.openai_api_key,
            fast_model=settings.llm_model_fast or smart,
            smart_model=smart,
            enable_thinking=settings.llm_enable_thinking,
            max_output_tokens=settings.llm_max_output_tokens,
        )
    raise ModelResolutionError(f"未知的 LLM_PROVIDER: {provider!r}", code="MODEL_RESOLUTION_ERROR")


def chat_model(
    spec: ModelSpec,
    *,
    purpose: str,
    escalate: int = 0,
    temperature: float | None = None,
    max_output_tokens: int | None = None,
) -> ChatModel:
    """按用途建出这次调用要用的模型句柄。**唯一**的客户端实例化点。"""
    model = spec.model_for(purpose, escalate=escalate)
    max_out = max_output_tokens or spec.max_output_tokens or settings.llm_max_output_tokens
    if spec.provider == "stub":
        llm: BaseChatModel = StubChatModel(
            model_name=model, temperature=temperature, max_tokens=max_out
        )
    else:
        llm = ChatOpenAI(
            model=model,
            base_url=spec.base_url or None,
            api_key=SecretStr(spec.api_key),
            temperature=temperature,
            timeout=settings.llm_request_timeout_seconds,
            max_retries=settings.llm_max_retries,
            # 兼容网关多数只实现 /chat/completions，不具备 Responses API。
            use_responses_api=False,
            extra_body=_extra_body(spec, max_out),
        )
    return ChatModel(
        llm=llm,
        purpose=purpose,
        provider=spec.provider,
        model=model,
        price=spec.price_for(model),
        billing_mode=spec.billing_mode,
        connection_id=spec.connection_id,
    )


def _extra_body(spec: ModelSpec, max_output_tokens: int) -> dict[str, object]:
    """透传给请求体的字段。

    ``max_tokens`` 走 ``extra_body`` 而不是 ChatOpenAI 的 ``max_tokens`` 字段：
    后者会被改写成 ``max_completion_tokens``（2024-09 之后官方 API 的字段名），
    而 DashScope / DeepSeek 这些兼容网关认的还是 ``max_tokens``。
    ``enable_thinking`` 是 qwen 系私有参数，非 DashScope 不发送。
    """
    body: dict[str, object] = {"max_tokens": max_output_tokens}
    if spec.enable_thinking is not None:
        body["enable_thinking"] = bool(spec.enable_thinking)
    return body


__all__ = [
    "FAST",
    "PURPOSE_TIERS",
    "SMART",
    "ChatModel",
    "ModelResolutionError",
    "ModelSpec",
    "chat_model",
    "platform_spec",
    "resolve_model",
]
