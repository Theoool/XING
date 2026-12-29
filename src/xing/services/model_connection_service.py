"""模型连接的 CRUD、校验与连接测试。"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from xing.core.config import settings
from xing.core.errors import ApiError
from xing.core.model_secrets import (
    decrypt_secret,
    encrypt_secret,
    secret_fingerprint,
    secret_last4,
)
from xing.llm.embedding import OpenAIEmbedder
from xing.llm.factory import ModelSpec, chat_model
from xing.llm.provider_presets import get_preset, is_trusted_host
from xing.models.model_connection import ModelConnection, WorkspaceModelSetting
from xing.models.runtime import LlmPurpose
from xing.schemas.model_connection import (
    ModelConnectionCheckOut,
    ModelConnectionCreate,
    ModelConnectionOut,
    ModelConnectionTestOut,
    ModelConnectionTestRequest,
    ModelConnectionUpdate,
    WorkspaceModelSettingsOut,
    WorkspaceModelSettingsUpdate,
)

log = structlog.get_logger(__name__)

MAX_CONNECTIONS_PER_OWNER = 10


def _owner_aad(owner_type: str, owner_id: UUID, connection_id: UUID) -> str:
    return f"model_connection:{owner_type}:{owner_id}:{connection_id}"


def _owner_filter(owner_type: str, owner_id: UUID) -> tuple[Any, ...]:
    if owner_type == "USER":
        return (ModelConnection.owner_type == "USER", ModelConnection.owner_user_id == owner_id)
    return (
        ModelConnection.owner_type == "WORKSPACE",
        ModelConnection.workspace_id == owner_id,
    )


def _validate_outbound_url(url: str, *, known: bool = False) -> None:
    parts = urlsplit(url)
    if parts.username or parts.password:
        raise ApiError(422, "BASE_URL_NOT_ALLOWED", "Base URL 不能包含用户名或密码")
    if parts.scheme not in {"https", "http"}:
        raise ApiError(422, "BASE_URL_NOT_ALLOWED", "Base URL 必须以 https:// 或 http:// 开头")
    host = parts.hostname
    if not host:
        raise ApiError(422, "BASE_URL_NOT_ALLOWED", "Base URL 缺少主机名")
    if parts.scheme == "http" and host not in {"localhost", "127.0.0.1", "::1"}:
        raise ApiError(422, "BASE_URL_NOT_ALLOWED", "非本机地址必须使用 https://")
    if known:
        return
    try:
        infos = socket.getaddrinfo(
            host, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM
        )
    except OSError as exc:
        raise ApiError(422, "BASE_URL_UNRESOLVED", f"无法解析 Base URL 主机: {host}") from exc
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if ip.is_loopback and settings.is_dev:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ApiError(422, "BASE_URL_NOT_ALLOWED", "Base URL 不能指向内网或保留地址")


def _normalize_base_url(provider: str, raw: str | None) -> str:
    preset = get_preset(provider)
    if preset is None:
        raise ApiError(422, "UNKNOWN_PROVIDER", f"不支持的模型厂商: {provider}")
    if not raw and not preset.base_url:
        raise ApiError(422, "BASE_URL_REQUIRED", "自定义厂商必须填写 Base URL")
    base = (raw or preset.base_url or "").strip().rstrip("/")
    host = urlsplit(base).hostname
    known = bool(preset.base_url and base == preset.base_url) or is_trusted_host(host)
    _validate_outbound_url(base, known=known)
    return base


def _validate_payload(
    *,
    provider: str,
    name: str,
    capabilities: list[str],
    chat_model: str | None,
    embedding_model: str | None,
    embedding_dim: int | None,
    fast_model: str | None,
    smart_model: str | None,
) -> None:
    if get_preset(provider) is None:
        raise ApiError(422, "UNKNOWN_PROVIDER", f"不支持的模型厂商: {provider}")
    if not name.strip():
        raise ApiError(422, "INVALID_NAME", "连接名称不能为空")
    if not capabilities:
        raise ApiError(422, "CAPABILITY_REQUIRED", "至少选择一种能力")
    if len(set(capabilities)) != len(capabilities):
        raise ApiError(422, "DUPLICATE_CAPABILITY", "能力不能重复")
    if "CHAT" in capabilities and not chat_model:
        raise ApiError(422, "CHAT_MODEL_REQUIRED", "Chat 连接必须填写模型名")
    if "EMBEDDING" in capabilities:
        if not embedding_model:
            raise ApiError(422, "EMBEDDING_MODEL_REQUIRED", "Embedding 连接必须填写模型名")
        if embedding_dim != 1024:
            raise ApiError(
                422,
                "EMBEDDING_DIM_UNSUPPORTED",
                "当前向量列与 HNSW 索引固定为 1024 维，Embedding 维度必须是 1024",
            )
    if "CHAT" not in capabilities and (fast_model or smart_model):
        raise ApiError(422, "CHAT_MODEL_REQUIRED", "只有 Chat 连接才能设置 fast/smart 模型")


async def _new_id(session: AsyncSession) -> UUID:
    value = await session.scalar(select(func.uuidv7()))
    assert value is not None
    return UUID(str(value))


async def _clear_defaults(
    session: AsyncSession, *, owner_type: str, owner_id: UUID, exclude: UUID | None = None
) -> None:
    stmt = update(ModelConnection).where(
        *_owner_filter(owner_type, owner_id), ModelConnection.is_default.is_(True)
    )
    if exclude is not None:
        stmt = stmt.where(ModelConnection.id != exclude)
    await session.execute(
        stmt.values(is_default=False).execution_options(synchronize_session=False)
    )


def to_out(row: ModelConnection) -> ModelConnectionOut:
    return ModelConnectionOut(
        id=row.id,
        owner_type=row.owner_type,
        workspace_id=row.workspace_id,
        name=row.name,
        provider=row.provider,
        base_url=row.base_url,
        key_last4=row.api_key_last4,
        has_api_key=True,
        capabilities=list(row.capabilities or []),
        chat_model=row.chat_model,
        embedding_model=row.embedding_model,
        fast_model=row.fast_model,
        smart_model=row.smart_model,
        embedding_dim=row.embedding_dim,
        input_price_per_1k=row.input_price_per_1k,
        output_price_per_1k=row.output_price_per_1k,
        max_output_tokens=row.max_output_tokens,
        is_default=row.is_default,
        status=row.status,
        last_tested_at=row.last_tested_at,
        last_test_ok=row.last_test_ok,
        last_test_error=row.last_test_error,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def list_connections(
    session: AsyncSession, *, owner_type: str, owner_id: UUID
) -> list[ModelConnectionOut]:
    rows = (
        await session.execute(
            select(ModelConnection)
            .where(*_owner_filter(owner_type, owner_id))
            .order_by(ModelConnection.is_default.desc(), ModelConnection.created_at.desc())
        )
    ).scalars().all()
    return [to_out(row) for row in rows]


async def get_connection(
    session: AsyncSession, *, owner_type: str, owner_id: UUID, connection_id: UUID
) -> ModelConnection:
    row = (
        await session.execute(
            select(ModelConnection).where(
                ModelConnection.id == connection_id,
                *_owner_filter(owner_type, owner_id),
            )
        )
    ).scalar_one_or_none()
    if row is None:
        raise ApiError(404, "MODEL_CONNECTION_NOT_FOUND", "模型连接不存在")
    return row


async def create_connection(
    session: AsyncSession,
    *,
    owner_type: str,
    owner_id: UUID,
    user_id: UUID,
    payload: ModelConnectionCreate,
) -> ModelConnectionOut:
    _validate_payload(
        provider=payload.provider,
        name=payload.name,
        capabilities=list(payload.capabilities),
        chat_model=payload.chat_model,
        embedding_model=payload.embedding_model,
        embedding_dim=payload.embedding_dim,
        fast_model=payload.fast_model,
        smart_model=payload.smart_model,
    )
    base_url = _normalize_base_url(payload.provider, payload.base_url)
    total = int(
        await session.scalar(
            select(func.count())
            .select_from(ModelConnection)
            .where(*_owner_filter(owner_type, owner_id))
        )
        or 0
    )
    if total >= MAX_CONNECTIONS_PER_OWNER:
        raise ApiError(
            409,
            "MODEL_CONNECTION_LIMIT",
            f"最多只能创建 {MAX_CONNECTIONS_PER_OWNER} 个模型连接",
        )

    connection_id = await _new_id(session)
    aad = _owner_aad(owner_type, owner_id, connection_id)
    is_default = payload.is_default or total == 0
    if is_default:
        await _clear_defaults(session, owner_type=owner_type, owner_id=owner_id)

    row = ModelConnection(
        id=connection_id,
        owner_type=owner_type,
        owner_user_id=owner_id if owner_type == "USER" else None,
        workspace_id=owner_id if owner_type == "WORKSPACE" else None,
        name=payload.name,
        provider=payload.provider,
        base_url=base_url,
        api_key_ciphertext=encrypt_secret(payload.api_key, aad=aad),
        api_key_last4=secret_last4(payload.api_key),
        api_key_fingerprint=secret_fingerprint(payload.api_key),
        key_version=1,
        capabilities=list(payload.capabilities),
        chat_model=payload.chat_model,
        embedding_model=payload.embedding_model,
        fast_model=payload.fast_model,
        smart_model=payload.smart_model,
        embedding_dim=payload.embedding_dim if "EMBEDDING" in payload.capabilities else None,
        input_price_per_1k=payload.input_price_per_1k,
        output_price_per_1k=payload.output_price_per_1k,
        max_output_tokens=payload.max_output_tokens,
        is_default=is_default,
        status="ACTIVE",
        created_by=user_id,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "MODEL_CONNECTION_NAME_TAKEN", "同名模型连接已存在") from exc
    await session.refresh(row)
    log.info(
        "model_connection.created",
        connection_id=str(row.id),
        owner_type=owner_type,
        provider=row.provider,
    )
    return to_out(row)


async def update_connection(
    session: AsyncSession,
    *,
    owner_type: str,
    owner_id: UUID,
    connection_id: UUID,
    payload: ModelConnectionUpdate,
) -> ModelConnectionOut:
    row = await get_connection(
        session, owner_type=owner_type, owner_id=owner_id, connection_id=connection_id
    )
    changes = payload.model_dump(exclude_unset=True)

    provider = str(changes.get("provider") or row.provider)
    name = str(changes.get("name") or row.name)
    capabilities = list(changes.get("capabilities") or row.capabilities or [])
    chat_model = changes.get("chat_model", row.chat_model)
    embedding_model = changes.get("embedding_model", row.embedding_model)
    embedding_dim = changes.get("embedding_dim", row.embedding_dim)
    fast_model = changes.get("fast_model", row.fast_model)
    smart_model = changes.get("smart_model", row.smart_model)

    _validate_payload(
        provider=provider,
        name=name,
        capabilities=capabilities,
        chat_model=chat_model,
        embedding_model=embedding_model,
        embedding_dim=embedding_dim,
        fast_model=fast_model,
        smart_model=smart_model,
    )

    if "base_url" in changes:
        row.base_url = _normalize_base_url(provider, changes.get("base_url"))
    elif "provider" in changes:
        # 只改厂商时不能沿用旧厂商的 URL：DeepSeek 的地址配 OpenAI 的模型
        # 只会得到 404，而且报错不会指出是配置串了。
        row.base_url = _normalize_base_url(provider, None)

    row.name = name
    row.provider = provider
    row.capabilities = capabilities
    row.chat_model = chat_model
    row.embedding_model = embedding_model
    row.fast_model = fast_model
    row.smart_model = smart_model
    row.embedding_dim = embedding_dim if "EMBEDDING" in capabilities else None
    if "input_price_per_1k" in changes:
        row.input_price_per_1k = changes["input_price_per_1k"]
    if "output_price_per_1k" in changes:
        row.output_price_per_1k = changes["output_price_per_1k"]
    if "max_output_tokens" in changes:
        row.max_output_tokens = changes["max_output_tokens"]
    if "status" in changes and changes["status"] is not None:
        row.status = str(changes["status"])

    api_key = changes.get("api_key")
    if api_key:
        aad = _owner_aad(owner_type, owner_id, row.id)
        row.api_key_ciphertext = encrypt_secret(str(api_key), aad=aad)
        row.api_key_last4 = secret_last4(str(api_key))
        row.api_key_fingerprint = secret_fingerprint(str(api_key))
        row.key_version += 1
        row.last_test_ok = None
        row.last_test_error = None
        row.last_tested_at = None

    if changes.get("is_default") is True:
        await _clear_defaults(session, owner_type=owner_type, owner_id=owner_id, exclude=row.id)
        row.is_default = True
    elif changes.get("is_default") is False:
        row.is_default = False

    row.updated_at = datetime.now(UTC)
    try:
        async with session.begin_nested():
            await session.flush()
    except IntegrityError as exc:
        raise ApiError(409, "MODEL_CONNECTION_NAME_TAKEN", "同名模型连接已存在") from exc
    await session.refresh(row)
    log.info("model_connection.updated", connection_id=str(row.id), owner_type=owner_type)
    return to_out(row)


async def delete_connection(
    session: AsyncSession, *, owner_type: str, owner_id: UUID, connection_id: UUID
) -> None:
    row = await get_connection(
        session, owner_type=owner_type, owner_id=owner_id, connection_id=connection_id
    )
    was_default = row.is_default
    await session.delete(row)
    # FK 只会把 embedding_connection_id 置空，模型名/维度还是旧值；这里一并清掉，
    # 避免设置页显示「没有连接，但还写着旧模型」。
    await session.execute(
        update(WorkspaceModelSetting)
        .where(WorkspaceModelSetting.embedding_connection_id == connection_id)
        .values(embedding_connection_id=None, embedding_model=None, embedding_dim=None)
    )
    await session.flush()

    if was_default:
        replacement = (
            await session.execute(
                select(ModelConnection)
                .where(*_owner_filter(owner_type, owner_id), ModelConnection.status == "ACTIVE")
                .order_by(ModelConnection.created_at.asc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if replacement is not None:
            replacement.is_default = True
            await session.flush()
    log.info("model_connection.deleted", connection_id=str(connection_id), owner_type=owner_type)


async def set_default(
    session: AsyncSession, *, owner_type: str, owner_id: UUID, connection_id: UUID
) -> ModelConnectionOut:
    row = await get_connection(
        session, owner_type=owner_type, owner_id=owner_id, connection_id=connection_id
    )
    await _clear_defaults(session, owner_type=owner_type, owner_id=owner_id, exclude=row.id)
    row.is_default = True
    row.updated_at = datetime.now(UTC)
    await session.flush()
    await session.refresh(row)
    return to_out(row)


def _error_code(exc: BaseException) -> str:
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__.lower()
    if status == 401 or "authentication" in name:
        return "INVALID_API_KEY"
    if status == 404 or "notfound" in name:
        return "MODEL_NOT_FOUND"
    if status == 429:
        return "RATE_LIMITED"
    if "timeout" in name:
        return "CONNECTION_TIMEOUT"
    if "connection" in name:
        return "CONNECTION_FAILED"
    if status is not None:
        return f"PROVIDER_HTTP_{status}"
    return "TEST_FAILED"


async def _check_chat(
    *, provider: str, base_url: str, api_key: str, model: str
) -> None:
    """用一次 8 token 的 ping 确认 /chat/completions 可用（走唯一的模型工厂）。"""
    spec = ModelSpec(
        provider=provider,
        base_url=base_url or "",
        api_key=api_key,
        fast_model=model,
        smart_model=model,
        billing_mode="BYOK",
        enable_thinking=settings.llm_enable_thinking if provider == "dashscope" else None,
    )
    chat = chat_model(spec, purpose=LlmPurpose.TOOL_DECISION, max_output_tokens=8)
    await chat.llm.ainvoke("ping", config=chat.config())


async def _check_embedding(*, api_key: str, base_url: str, model: str, dimensions: int) -> None:
    embedder = OpenAIEmbedder(api_key=api_key, base_url=base_url or "")
    response = await embedder.embed(model=model, texts=["ping"], dimensions=dimensions)
    if len(response.vectors) != 1 or len(response.vectors[0]) != dimensions:
        raise RuntimeError(f"Embedding 返回维度不符: 期望 {dimensions}")


async def test_connection(
    session: AsyncSession,
    *,
    owner_type: str,
    owner_id: UUID,
    connection_id: UUID,
    payload: ModelConnectionTestRequest,
) -> ModelConnectionTestOut:
    row = await get_connection(
        session, owner_type=owner_type, owner_id=owner_id, connection_id=connection_id
    )
    aad = _owner_aad(owner_type, owner_id, row.id)
    try:
        api_key = decrypt_secret(row.api_key_ciphertext, aad=aad)
    except RuntimeError as exc:
        raise ApiError(500, "MODEL_KEY_DECRYPT_FAILED", str(exc)) from exc

    checks: list[ModelConnectionCheckOut] = []
    capabilities = list(row.capabilities or [])
    if payload.capability:
        capabilities = [payload.capability]

    for capability in capabilities:
        model = payload.model or (row.chat_model if capability == "CHAT" else row.embedding_model)
        if not model:
            checks.append(
                ModelConnectionCheckOut(
                    capability=capability,
                    model="",
                    ok=False,
                    latency_ms=0,
                    error_code="MODEL_NOT_CONFIGURED",
                    message="没有配置模型名",
                )
            )
            continue
        started = time.perf_counter()
        try:
            if capability == "CHAT":
                await asyncio.wait_for(
                    _check_chat(
                        provider=row.provider,
                        base_url=row.base_url,
                        api_key=api_key,
                        model=model,
                    ),
                    timeout=settings.model_connection_test_timeout,
                )
            else:
                await asyncio.wait_for(
                    _check_embedding(
                        api_key=api_key,
                        base_url=row.base_url,
                        model=model,
                        dimensions=row.embedding_dim or 1024,
                    ),
                    timeout=settings.model_connection_test_timeout,
                )
            checks.append(
                ModelConnectionCheckOut(
                    capability=capability,
                    model=model,
                    ok=True,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                )
            )
        except Exception as exc:  # noqa: BLE001
            checks.append(
                ModelConnectionCheckOut(
                    capability=capability,
                    model=model,
                    ok=False,
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    error_code=_error_code(exc),
                    message=str(exc)[:500],
                )
            )

    ok = bool(checks) and all(check.ok for check in checks)
    first_error = next((check for check in checks if not check.ok), None)
    row.last_tested_at = datetime.now(UTC)
    row.last_test_ok = ok
    row.last_test_error = None if ok else (first_error.message if first_error else "连接测试失败")
    if ok:
        row.status = "ACTIVE"
    elif row.status == "ACTIVE":
        row.status = "INVALID"
    row.updated_at = datetime.now(UTC)
    await session.flush()
    await session.refresh(row)
    log.info(
        "model_connection.tested",
        connection_id=str(row.id),
        ok=ok,
        checks=[check.model_dump() for check in checks],
    )
    return ModelConnectionTestOut(
        ok=ok,
        checks=checks,
        error_code=first_error.error_code if first_error else None,
        message=first_error.message if first_error else None,
    )


async def get_workspace_settings(
    session: AsyncSession, *, workspace_id: UUID
) -> WorkspaceModelSettingsOut:
    row = await session.get(WorkspaceModelSetting, workspace_id)
    if row is None:
        return WorkspaceModelSettingsOut(
            workspace_id=workspace_id,
            embedding_connection_id=None,
            embedding_model=None,
            embedding_dim=None,
            updated_at=None,
        )
    return WorkspaceModelSettingsOut(
        workspace_id=row.workspace_id,
        embedding_connection_id=row.embedding_connection_id,
        embedding_model=row.embedding_model,
        embedding_dim=row.embedding_dim,
        updated_at=row.updated_at,
    )


async def update_workspace_settings(
    session: AsyncSession,
    *,
    workspace_id: UUID,
    user_id: UUID,
    payload: WorkspaceModelSettingsUpdate,
) -> WorkspaceModelSettingsOut:
    row = await session.get(WorkspaceModelSetting, workspace_id)
    if row is None:
        row = WorkspaceModelSetting(workspace_id=workspace_id)
        session.add(row)

    if payload.embedding_connection_id is None:
        row.embedding_connection_id = None
        row.embedding_model = None
        row.embedding_dim = None
    else:
        conn = await get_connection(
            session,
            owner_type="WORKSPACE",
            owner_id=workspace_id,
            connection_id=payload.embedding_connection_id,
        )
        if "EMBEDDING" not in (conn.capabilities or []):
            raise ApiError(422, "EMBEDDING_NOT_SUPPORTED", "该连接没有 Embedding 能力")
        if conn.status != "ACTIVE":
            raise ApiError(422, "MODEL_CONNECTION_DISABLED", "该连接当前不可用")
        if payload.embedding_model and payload.embedding_model != conn.embedding_model:
            raise ApiError(422, "EMBEDDING_MODEL_MISMATCH", "模型名与连接配置不一致")
        row.embedding_connection_id = conn.id
        row.embedding_model = conn.embedding_model
        row.embedding_dim = conn.embedding_dim or 1024

    row.updated_by = user_id
    row.updated_at = datetime.now(UTC)
    await session.flush()
    await session.refresh(row)
    return WorkspaceModelSettingsOut(
        workspace_id=row.workspace_id,
        embedding_connection_id=row.embedding_connection_id,
        embedding_model=row.embedding_model,
        embedding_dim=row.embedding_dim,
        updated_at=row.updated_at,
    )


__all__ = [
    "MAX_CONNECTIONS_PER_OWNER",
    "create_connection",
    "delete_connection",
    "get_connection",
    "get_workspace_settings",
    "list_connections",
    "set_default",
    "test_connection",
    "to_out",
    "update_connection",
    "update_workspace_settings",
]
