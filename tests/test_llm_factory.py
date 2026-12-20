"""模型工厂：BYOK 解析、平台默认、用途分档（规范 §5 / A2）。

``resolve_model`` 的优先级是「显式钉住的连接 → 用户默认 → 工作区默认 → 平台默认」。
每条都对应一种线上会真实发生的配置，所以逐条钉住；连接不能跨租户用这一条
单独测 —— 那是数据泄漏，不只是解析错误。
"""

from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import WorkerSession, bind_worker_tenant
from xing.llm.factory import ModelSpec, chat_model, platform_spec, resolve_model
from xing.llm.stub import StubChatModel
from xing.models.runtime import LlmPurpose
from xing.schemas.model_connection import ModelConnectionCreate
from xing.services import model_connection_service


@pytest.fixture
async def tenant():
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        user_id = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'factory-test') returning id"
                ),
                {"email": f"factory-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('factory-test', :uid) returning id"
                ),
                {"uid": user_id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "insert into workspace_members (workspace_id, user_id, role) "
                "values (:ws, :uid, 'OWNER')"
            ),
            {"ws": ws_id, "uid": user_id},
        )
    yield ws_id, user_id
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": ws_id})
        await conn.execute(text("delete from users where id = :id"), {"id": user_id})
    await admin.dispose()


async def _connection(owner_type: str, owner_id: UUID, user_id: UUID, **overrides):
    payload = {
        "name": f"conn-{uuid4().hex[:8]}",
        "provider": "deepseek",
        "api_key": "sk-factory-test-1234",
        "capabilities": ["CHAT"],
        "chat_model": "deepseek-chat",
        "input_price_per_1k": Decimal("0.00027"),
        "output_price_per_1k": Decimal("0.0011"),
        "is_default": True,
    }
    payload.update(overrides)
    async with WorkerSession() as session:
        return await model_connection_service.create_connection(
            session,
            owner_type=owner_type,
            owner_id=owner_id,
            user_id=user_id,
            payload=ModelConnectionCreate(**payload),
        )


async def test_platform_default_uses_stub_without_any_connection(tenant) -> None:
    ws, user = tenant
    async with WorkerSession() as session:
        spec = await resolve_model(session, workspace_id=ws, user_id=user)
    # conftest 把 LLM_PROVIDER 钉成 stub：没有 BYOK 连接时落回平台默认
    assert spec.provider == "stub"
    assert spec.billing_mode == "PLATFORM"
    assert spec.connection_id is None
    chat = chat_model(spec, purpose=LlmPurpose.SELF_CHECK)
    assert isinstance(chat.llm, StubChatModel)
    # 平台默认的价格来自全局价格表（stub-1 在表里），账本要能算钱
    assert chat.price is not None
    assert chat.price.input_per_1k > 0


async def test_user_default_connection_wins(tenant) -> None:
    ws, user = tenant
    conn = await _connection("USER", user, user)
    async with WorkerSession() as session:
        spec = await resolve_model(session, workspace_id=ws, user_id=user)
    assert spec.billing_mode == "BYOK"
    assert spec.connection_id == conn.id
    assert spec.smart_model == "deepseek-chat"
    assert spec.provider == "deepseek"
    assert spec.api_key, "BYOK 的 Key 必须被解出来（不是密文）"
    chat = chat_model(spec, purpose=LlmPurpose.SELF_CHECK)
    assert chat.price is not None
    assert chat.price.input_per_1k == Decimal("0.00027")


async def test_workspace_default_connection_is_used_when_no_user_default(tenant) -> None:
    ws, user = tenant
    conn = await _connection("WORKSPACE", ws, user)
    async with WorkerSession() as session:
        spec = await resolve_model(session, workspace_id=ws, user_id=user)
    assert spec.billing_mode == "BYOK"
    assert spec.connection_id == conn.id


async def test_byok_connections_are_visible_under_the_worker_tenant(tenant) -> None:
    """``invoke_graph`` 里 resolve_model 是在绑了租户之后调的（xing_worker_scoped + RLS）。

    这一条钉住的就是那次查询在 RLS 下真的能看见自己的连接：个人连接靠
    ``owner_user_id = current_user_id`` 的 owner policy，工作区连接靠
    ``worker_scoped_access``。看不见的话 BYOK 会静默退回平台默认 —— 用户的
    Key 明明配了却不生效，而且没有任何报错。
    """
    ws, user = tenant
    personal = await _connection("USER", user, user)
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        async with WorkerSession() as session:
            spec = await resolve_model(session, workspace_id=ws, user_id=user)
    assert spec.connection_id == personal.id
    assert spec.billing_mode == "BYOK"


async def test_workspace_connection_is_visible_under_the_worker_tenant(tenant) -> None:
    ws, user = tenant
    shared = await _connection("WORKSPACE", ws, user, is_default=False)
    # 同名默认连接不能有两个：把工作区连接设为默认后，用户没有个人连接时应命中它
    async with WorkerSession() as session:
        await session.execute(
            text("update model_connections set is_default = true where id = :id"),
            {"id": shared.id},
        )
        await session.commit()
    with bind_worker_tenant(workspace_id=ws, user_id=user):
        async with WorkerSession() as session:
            spec = await resolve_model(session, workspace_id=ws, user_id=user)
    assert spec.connection_id == shared.id
    assert spec.billing_mode == "BYOK"


async def test_connection_of_another_user_is_not_usable(tenant) -> None:
    ws, user = tenant
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        other = (
            await conn.execute(
                text(
                    "insert into users (email, display_name) "
                    "values (:email, 'factory-other') returning id"
                ),
                {"email": f"factory-other-{uuid4()}@x.test"},
            )
        ).scalar_one()
    foreign = await _connection("USER", other, other)
    async with WorkerSession() as session:
        spec = await resolve_model(session, workspace_id=ws, user_id=user, connection_id=foreign.id)
    assert spec.connection_id is None, "别人的连接不能被钉进来"
    assert spec.billing_mode == "PLATFORM"
    async with admin.begin() as conn:
        await conn.execute(text("delete from users where id = :id"), {"id": other})
    await admin.dispose()


def test_purpose_tiering_and_escalation() -> None:
    spec = ModelSpec(
        provider="stub", base_url="", api_key="", fast_model="fast-m", smart_model="smart-m"
    )
    assert spec.model_for(LlmPurpose.ANALYZE) == "fast-m"
    assert spec.model_for(LlmPurpose.SELF_CHECK) == "fast-m"
    assert spec.model_for(LlmPurpose.TOOL_DECISION) == "fast-m"
    assert spec.model_for(LlmPurpose.GENERATE) == "smart-m"
    assert spec.model_for(LlmPurpose.PLAN) == "smart-m"
    # 未列入的用途一律 smart：不认识的用途宁可多花钱
    assert spec.model_for("brand_new_purpose") == "smart-m"
    # escalate 往上走一档，到顶就停
    assert spec.model_for(LlmPurpose.ANALYZE, escalate=1) == "smart-m"
    assert spec.model_for(LlmPurpose.GENERATE, escalate=3) == "smart-m"


def test_platform_spec_is_stub_in_tests() -> None:
    spec = platform_spec()
    assert spec.provider == "stub"
    assert spec.smart_model == settings.llm_model or spec.smart_model == "stub-1"


def test_blank_agent_backend_means_all_legacy(monkeypatch) -> None:
    """compose 的 ``${AGENT_BACKEND:-}`` 未设时是空串：必须当成空 dict，不能让进程起不来。"""
    from xing.core.config import Settings

    monkeypatch.setenv("AGENT_BACKEND", "")
    parsed = Settings()
    assert parsed.agent_backend == {}
    assert parsed.agent_backend_for("write_content") == "legacy"

    monkeypatch.setenv("AGENT_BACKEND", '{"write_content": "langgraph"}')
    parsed = Settings()
    assert parsed.agent_backend_for("write_content") == "langgraph"
