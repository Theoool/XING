"""ASK 对话闭环：导入 → 提问 → 引用 → 保存为资产。"""

from __future__ import annotations

from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.agents.provider import StubProvider
from xing.core.config import settings

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"ask-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _import_asset(client: AsyncClient, workspace_id: str) -> str:
    imported = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/import",
        json={
            "title": "内容资产的核心",
            "text": (
                "内容资产的核心不是生成，而是判断。"
                "判断需要三个东西：我是谁、我凭什么说、别人在怎么说。"
                "没有这三样，生成越快，废话越多。"
            ) * 20,
            "asset_type": "NOTE",
            "asset_kind": "SOURCE",
            "source_type": "PASTE",
        },
    )
    assert imported.status_code == 201, imported.text
    return imported.json()["asset"]["id"]


async def test_ask_workspace_scope_and_save(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    asset_id = await _import_asset(client, workspace_id)

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations",
        json={"title": "问内容", "scope_type": "WORKSPACE"},
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]
    assert created.json()["kind"] == "ASK"
    assert created.json()["scope_type"] == "WORKSPACE"

    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages",
        json={"content": "内容资产的核心是什么？"},
    )
    assert sent.status_code == 200, sent.text
    payload = sent.json()
    assistant = payload["assistant_message"]
    assert assistant["role"] == "assistant"
    assert assistant["content"]
    citations = assistant["metadata"]["citations"]
    assert citations, "RAG 回答必须有引用"
    assert any(
        item["source_type"] == "CONTENT" and item["source_id"] == asset_id
        for item in citations
    )

    detail = await client.get(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}"
    )
    assert detail.status_code == 200, detail.text
    assert len(detail.json()["messages"]) == 2

    saved = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages/"
        f"{assistant['id']}/save-as-asset"
    )
    assert saved.status_code == 201, saved.text
    assert saved.json()["source_type"] == "CHAT"
    assert saved.json()["asset_kind"] == "DERIVED"
    assert saved.json()["current_version"]["body"] == assistant["content"]


async def test_ask_archived_asset_is_explained(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    asset_id = await _import_asset(client, workspace_id)
    archived = await client.post(
        f"{API}/workspaces/{workspace_id}/assets/{asset_id}/archive"
    )
    assert archived.status_code == 200, archived.text

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations",
        json={"scope_type": "WORKSPACE"},
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]
    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages",
        json={"content": "这篇资产说了什么？"},
    )
    assert sent.status_code == 200, sent.text
    assistant = sent.json()["assistant_message"]
    assert "已归档" in assistant["content"]
    assert assistant["metadata"]["citations"] == []

    rejected = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations",
        json={"scope_type": "ASSET", "scope_id": asset_id},
    )
    assert rejected.status_code == 409
    assert rejected.json()["code"] == "ASSET_ARCHIVED"


async def test_ask_asset_scope(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    asset_id = await _import_asset(client, workspace_id)
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations",
        json={"scope_type": "ASSET", "scope_id": asset_id},
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]

    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages",
        json={"content": "这篇资产说了什么？"},
    )
    assert sent.status_code == 200, sent.text
    citations = sent.json()["assistant_message"]["metadata"]["citations"]
    assert citations
    assert all(item["source_type"] == "CONTENT" for item in citations)
    assert all(item["source_id"] == asset_id for item in citations)


async def test_ask_workspace_embeds_once(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    """workspace 范围一次提问只应向量化一次。

    两路检索（知识库 / 内容资产）各自内部调一次 ``embed_query`` 时，同一句话
    会被算两遍 —— 两次结果逐位相同，纯属浪费。计数器挂在 ``StubProvider.embed``
    这个唯一汇聚点上：``retrieval/content.py`` 用的是
    ``from .service import embed_query`` 的模块级绑定，只 patch
    ``service.embed_query`` 会漏掉它，改前也数不到 2 次。
    """
    workspace_id = workspace["id"]
    # 导入本身会分块并向量化，先做完再装计数器，避免污染。
    await _import_asset(client, workspace_id)

    batches: list[list[str]] = []
    original_embed = StubProvider.embed

    async def counting_embed(
        self, *, model: str, texts: list[str], dimensions: int
    ) -> object:
        batches.append(list(texts))
        return await original_embed(self, model=model, texts=texts, dimensions=dimensions)

    monkeypatch.setattr(StubProvider, "embed", counting_embed)

    created = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations",
        json={"scope_type": "WORKSPACE"},
    )
    assert created.status_code == 201, created.text
    conversation_id = created.json()["id"]

    question = "内容资产的核心是什么？"
    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/ask/conversations/{conversation_id}/messages",
        json={"content": question},
    )
    assert sent.status_code == 200, sent.text

    embedded = [item for batch in batches for item in batch]
    assert embedded == [question], (
        f"workspace 范围一次提问应只向量化一次，实际 {len(embedded)} 次：{embedded}"
    )
    # 防止「没有检索所以没有 embedding」的假通过。
    assert sent.json()["assistant_message"]["metadata"]["citations"]
