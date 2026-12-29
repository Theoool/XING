from __future__ import annotations

from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.core.model_secrets import decrypt_secret, encrypt_secret, secret_last4
from xing.db.session import SessionLocal
from xing.models.core import User


def test_secret_roundtrip():
    token = encrypt_secret("sk-test-1234567890", aad="model_connection:USER:u:c")
    assert token != "sk-test-1234567890"
    assert decrypt_secret(token, aad="model_connection:USER:u:c") == "sk-test-1234567890"
    assert secret_last4("sk-test-1234567890") == "7890"


async def test_model_connection_crud_never_returns_key(client):
    name = f"测试连接-{uuid4().hex[:8]}"
    created = await client.post(
        "/api/v1/me/model-connections",
        json={
            "name": name,
            "provider": "deepseek",
            "api_key": "sk-test-1234567890",
            "capabilities": ["CHAT"],
            "chat_model": "deepseek-chat",
            "is_default": True,
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["name"] == name
    assert body["key_last4"] == "7890"
    assert body["has_api_key"] is True
    assert "api_key" not in body
    assert "api_key_ciphertext" not in body
    connection_id = body["id"]

    listed = await client.get("/api/v1/me/model-connections")
    assert listed.status_code == 200
    assert any(row["id"] == connection_id for row in listed.json())

    updated = await client.patch(
        f"/api/v1/me/model-connections/{connection_id}",
        json={"name": name + "-改名"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["name"] == name + "-改名"
    assert updated.json()["key_last4"] == "7890"

    deleted = await client.delete(f"/api/v1/me/model-connections/{connection_id}")
    assert deleted.status_code == 204


async def test_model_connection_is_user_isolated(client, auth_headers):
    name = f"私有连接-{uuid4().hex[:8]}"
    created = await client.post(
        "/api/v1/me/model-connections",
        json={
            "name": name,
            "provider": "openai",
            "api_key": "sk-private-1234",
            "capabilities": ["CHAT"],
            "chat_model": "gpt-4o-mini",
        },
    )
    assert created.status_code == 201, created.text
    connection_id = created.json()["id"]

    async with SessionLocal() as db:
        other = User(email=f"model-other-{uuid4()}@x.test", display_name="other")
        db.add(other)
        await db.commit()
        await db.refresh(other)

    headers = await auth_headers(other.id)
    other_list = await client.get("/api/v1/me/model-connections", headers=headers)
    assert other_list.status_code == 200
    assert all(row["id"] != connection_id for row in other_list.json())

    forbidden = await client.patch(
        f"/api/v1/me/model-connections/{connection_id}",
        headers=headers,
        json={"name": "偷改"},
    )
    assert forbidden.status_code == 404

    await client.delete(f"/api/v1/me/model-connections/{connection_id}")


async def test_default_is_promoted_after_delete(client):
    prefix = uuid4().hex[:8]
    first = await client.post(
        "/api/v1/me/model-connections",
        json={
            "name": f"默认-{prefix}",
            "provider": "deepseek",
            "api_key": "sk-test-default",
            "capabilities": ["CHAT"],
            "chat_model": "deepseek-chat",
            "is_default": True,
        },
    )
    assert first.status_code == 201, first.text
    first_id = first.json()["id"]

    second = await client.post(
        "/api/v1/me/model-connections",
        json={
            "name": f"备选-{prefix}",
            "provider": "deepseek",
            "api_key": "sk-test-backup",
            "capabilities": ["CHAT"],
            "chat_model": "deepseek-chat",
        },
    )
    assert second.status_code == 201, second.text
    second_id = second.json()["id"]

    assert (await client.delete(f"/api/v1/me/model-connections/{first_id}")).status_code == 204
    listed = await client.get("/api/v1/me/model-connections")
    rows = {row["id"]: row for row in listed.json()}
    assert rows[second_id]["is_default"] is True

    await client.delete(f"/api/v1/me/model-connections/{second_id}")


async def test_workspace_model_connection_and_embedding_setting(client):
    created_ws = await client.post(
        "/api/v1/workspaces", json={"name": f"模型工作区-{uuid4().hex[:8]}"}
    )
    assert created_ws.status_code == 201, created_ws.text
    workspace_id = created_ws.json()["id"]
    try:
        created = await client.post(
            f"/api/v1/workspaces/{workspace_id}/model-connections",
            json={
                "name": f"共享向量-{uuid4().hex[:8]}",
                "provider": "dashscope",
                "api_key": "sk-workspace-embed-1234",
                "capabilities": ["EMBEDDING"],
                "embedding_model": "text-embedding-v3",
                "embedding_dim": 1024,
                "is_default": True,
            },
        )
        assert created.status_code == 201, created.text
        connection_id = created.json()["id"]

        listed = await client.get(f"/api/v1/workspaces/{workspace_id}/model-connections")
        assert listed.status_code == 200
        assert any(row["id"] == connection_id for row in listed.json())

        updated = await client.put(
            f"/api/v1/workspaces/{workspace_id}/model-settings",
            json={"embedding_connection_id": connection_id, "embedding_model": "text-embedding-v3"},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["embedding_connection_id"] == connection_id

        fetched = await client.get(f"/api/v1/workspaces/{workspace_id}/model-settings")
        assert fetched.status_code == 200
        assert fetched.json()["embedding_model"] == "text-embedding-v3"
    finally:
        admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
        async with admin.begin() as conn:
            await conn.execute(text("delete from workspaces where id = :id"), {"id": workspace_id})
        await admin.dispose()


def test_token_plan_base_url_is_trusted_without_dns(monkeypatch):
    """官方域名在代理网络里会解析到保留段，不能因此被 SSRF 校验拦下。"""
    from xing.llm.provider_presets import is_trusted_host
    from xing.services import model_connection_service as mcs

    base = "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1"

    def _no_dns(*args: object, **kwargs: object) -> object:
        raise AssertionError("trusted host should not be resolved")

    monkeypatch.setattr(mcs.socket, "getaddrinfo", _no_dns)

    assert is_trusted_host("token-plan.cn-beijing.maas.aliyuncs.com") is True
    assert is_trusted_host("dashscope.aliyuncs.com") is True
    assert is_trusted_host("aliyuncs.com.evil.test") is False
    assert is_trusted_host("127.0.0.1") is False
    assert mcs._normalize_base_url("dashscope", base) == base
