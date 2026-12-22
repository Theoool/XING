"""删除能力：集合、创作会话、创意。

这些资源的删除一度只有「归档」没有「删除」，于是用户在界面上看到的是
一堆再也清不掉的行。三条用例分别守住三件事：

- 删集合不删资产（``contents.collection_id`` 是 SET NULL，资产必须活下来）；
- 删会话连带信号与创意，但不碰产出的资产；
- 写了简报的创意不许删（否则简报会跟着 CASCADE 消失，写作链断在半路）。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import privileged_worker_session
from xing.models.creative import CreativeIdea, CreativeSession

API = "/api/v1"


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"delete-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created
    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(text("delete from workspaces where id = :id"), {"id": created["id"]})
    await admin.dispose()


async def _create_asset(client: AsyncClient, workspace_id: str, title: str) -> dict:
    response = await client.post(
        f"{API}/workspaces/{workspace_id}/assets",
        json={
            "title": title,
            "body": "正文第一段。\n\n正文第二段。",
            "asset_type": "NOTE",
            "asset_kind": "SOURCE",
            "summary": "删除测试",
            "source_type": "PASTE",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_delete_collection_keeps_assets(client: AsyncClient, workspace: dict) -> None:
    workspace_id = workspace["id"]
    asset = await _create_asset(client, workspace_id, "集合里的资产")
    collection = await client.post(
        f"{API}/workspaces/{workspace_id}/collections", json={"name": "临时分组"}
    )
    assert collection.status_code == 201, collection.text
    collection_id = collection.json()["id"]
    added = await client.post(
        f"{API}/workspaces/{workspace_id}/collections/{collection_id}/items/{asset['id']}"
    )
    assert added.status_code in (200, 201, 204), added.text

    deleted = await client.delete(
        f"{API}/workspaces/{workspace_id}/collections/{collection_id}"
    )
    assert deleted.status_code == 204, deleted.text

    listed = await client.get(f"{API}/workspaces/{workspace_id}/collections")
    assert all(row["id"] != collection_id for row in listed.json())

    # 资产必须还在，只是不再属于任何集合。
    detail = await client.get(f"{API}/workspaces/{workspace_id}/assets/{asset['id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["collection_id"] is None

    again = await client.delete(
        f"{API}/workspaces/{workspace_id}/collections/{collection_id}"
    )
    assert again.status_code == 404, again.text


async def test_delete_session_removes_children_but_not_asset(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    asset = await _create_asset(client, workspace_id, "会话参考的资产")
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/creative/sessions",
        json={
            "goal": "解释一次定价调整",
            "audience": "中小企业老板",
            "format": "ARTICLE",
            "source_scope": {"mode": "ASSET", "ids": [asset["id"]]},
        },
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    deleted = await client.delete(
        f"{API}/workspaces/{workspace_id}/creative/sessions/{session_id}"
    )
    assert deleted.status_code == 204, deleted.text

    async with privileged_worker_session() as db:
        assert await db.get(CreativeSession, UUID(session_id)) is None
        ideas = (
            await db.scalars(
                select(CreativeIdea).where(CreativeIdea.session_id == UUID(session_id))
            )
        ).all()
        assert ideas == []

    detail = await client.get(f"{API}/workspaces/{workspace_id}/assets/{asset['id']}")
    assert detail.status_code == 200, detail.text

    again = await client.delete(
        f"{API}/workspaces/{workspace_id}/creative/sessions/{session_id}"
    )
    assert again.status_code == 404, again.text


async def test_delete_idea_refuses_when_brief_exists(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    asset = await _create_asset(client, workspace_id, "创意参考资产")
    created = await client.post(
        f"{API}/workspaces/{workspace_id}/creative/sessions",
        json={
            "goal": "解释一次定价调整",
            "audience": "中小企业老板",
            "format": "ARTICLE",
            "source_scope": {"mode": "ASSET", "ids": [asset["id"]]},
        },
    )
    session_id = created.json()["id"]

    async with privileged_worker_session() as db:
        idea = CreativeIdea(
            workspace_id=UUID(workspace_id),
            session_id=UUID(session_id),
            idea_type="ANGLE",
            title="测试创意",
            one_liner="一句话概括",
            thesis="一句话论点",
            angle="切入角度",
            why_now="现在正好",
            why_you="因为你有十年定价经验",
            audience="中小企业老板",
            format="ARTICLE",
            differentiation="差异化",
            risk="风险",
            first_step="第一步",
            fit_score=80,
            novelty_score=70,
            risk_score=20,
            effort_score=40,
            evidence_refs=[
                {
                    "signal_id": str(uuid4()),
                    "asset_id": asset["id"],
                    "asset_version": 1,
                    "quote": "正文第一段。",
                    "source_type": "CONTENT",
                }
            ],
            source_asset_ids=[asset["id"]],
            basis=[],
            embedding=[0.0] * 1024,
            rank=1,
            status="PROPOSED",
        )
        db.add(idea)
        await db.commit()
        await db.refresh(idea)
        idea_id = str(idea.id)

    selected = await client.post(
        f"{API}/workspaces/{workspace_id}/creative/ideas/{idea_id}/select"
    )
    assert selected.status_code == 200, selected.text

    brief = await client.post(
        f"{API}/workspaces/{workspace_id}/creative/ideas/{idea_id}/brief",
        params={"content_type": "ARTICLE"},
    )
    assert brief.status_code in (200, 201, 202), brief.text

    refused = await client.delete(
        f"{API}/workspaces/{workspace_id}/creative/ideas/{idea_id}"
    )
    assert refused.status_code == 409, refused.text
    assert refused.json()["code"] == "IDEA_HAS_BRIEF"

    async with privileged_worker_session() as db:
        assert await db.get(CreativeIdea, UUID(idea_id)) is not None
