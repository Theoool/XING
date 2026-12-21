from __future__ import annotations

from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.llm import legacy_runtime as runtime
from xing.llm import model_resolver
from xing.llm.provider import StubProvider
from xing.models.model_connection import WorkspaceModelSetting
from xing.models.runtime import AgentRun, LlmCall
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
                    "values (:email, 'model-test') returning id"
                ),
                {"email": f"model-{uuid4()}@x.test"},
            )
        ).scalar_one()
        ws_id = (
            await conn.execute(
                text(
                    "insert into workspaces (name, created_by) "
                    "values ('model-test', :uid) returning id"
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


async def _create_connection(owner_id: UUID, user_id: UUID, **overrides):
    payload = {
        "name": f"conn-{uuid4().hex[:8]}",
        "provider": "deepseek",
        "api_key": "sk-resolver-test-1234",
        "capabilities": ["CHAT"],
        "chat_model": "deepseek-chat",
        "input_price_per_1k": Decimal("0"),
        "output_price_per_1k": Decimal("0"),
        "is_default": True,
    }
    payload.update(overrides)
    async with WorkerSession() as session:
        return await model_connection_service.create_connection(
            session,
            owner_type="USER",
            owner_id=owner_id,
            user_id=user_id,
            payload=ModelConnectionCreate(**payload),
        )


async def test_resolve_chat_uses_user_default_connection(tenant):
    ws, user = tenant
    created = await _create_connection(user, user)
    run_id = await runtime.start_run(
        runtime.RunSpec(
            workspace_id=ws,
            agent_name="t",
            goal="resolve",
            created_by=user,
        )
    )
    async with WorkerSession() as session:
        run = await session.get(AgentRun, run_id)
        resolved = await model_resolver.resolve_chat(session, run)
    assert str(resolved.connection_id) == str(created.id)
    assert resolved.billing_mode == "BYOK"
    assert resolved.model == "deepseek-chat"
    # 用户没填价格时，BYOK 预算为 0，不阻塞 token/step 预算
    assert resolved.price is not None
    assert resolved.price.input_per_1k == 0


async def test_embedding_uses_workspace_connection_and_records_it(tenant, monkeypatch):
    ws, user = tenant
    async with WorkerSession() as session:
        conn = await model_connection_service.create_connection(
            session,
            owner_type="WORKSPACE",
            owner_id=ws,
            user_id=user,
            payload=ModelConnectionCreate(
                name=f"embed-{uuid4().hex[:8]}",
                provider="deepseek",
                api_key="sk-embed-test-1234",
                capabilities=["EMBEDDING"],
                embedding_model="stub-embed",
                embedding_dim=1024,
                is_default=True,
            ),
        )
        session.add(
            WorkspaceModelSetting(
                workspace_id=ws,
                embedding_connection_id=conn.id,
                embedding_model="stub-embed",
                embedding_dim=1024,
                updated_by=user,
            )
        )
        await session.commit()

    monkeypatch.setattr(model_resolver, "_provider_of", lambda connection: StubProvider())

    run_id = await runtime.start_run(
        runtime.RunSpec(workspace_id=ws, agent_name="t", goal="embed", created_by=user)
    )
    vectors = await runtime.embed_texts(run_id, texts=["一段测试文本"])
    assert len(vectors) == 1
    assert len(vectors[0]) == 1024

    async with WorkerSession() as session:
        call = (
            await session.execute(select(LlmCall).where(LlmCall.run_id == run_id))
        ).scalar_one()
    assert str(call.connection_id) == str(conn.id)
    assert call.billing_mode == "BYOK"
    assert call.cost == Decimal(0)
