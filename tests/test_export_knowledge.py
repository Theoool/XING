"""P6：整库导出补上 atoms / 原件 / 关系。"""

from __future__ import annotations

import io
import json
import zipfile
from uuid import uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.worker import queue, runner

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"export-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": created["id"]}
        )
    await admin.dispose()


async def _upload(client: AsyncClient, workspace_id: str, data: bytes, filename: str) -> dict:
    presign = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/presign",
        json={"filename": filename, "size_bytes": len(data), "mime": "text/markdown"},
    )
    assert presign.status_code == 201, presign.text
    ticket = presign.json()
    async with httpx.AsyncClient(timeout=30) as direct:
        put = await direct.put(ticket["upload_url"], content=data, headers=ticket["headers"])
    assert put.status_code == 200, put.text
    commit = await client.post(
        f"{API}/workspaces/{workspace_id}/knowledge/assets/{ticket['asset_id']}/commit"
    )
    assert commit.status_code == 200, commit.text
    return commit.json()


async def _drain(workspace_id: str, max_tasks: int = 10) -> None:
    for _ in range(max_tasks):
        async with privileged_worker_session() as session:
            task = await queue.claim_one(
                session, worker_id="export-test", workspace_id=workspace_id
            )
            await session.commit()
        if task is None:
            return
        outcome = await runner.run_task(task.id, worker_id="export-test")
        assert outcome.status in {"SUCCEEDED", "SKIPPED"}, outcome


async def test_workspace_zip_contains_atoms_sources_and_relations(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    body = "导出的原子必须能回到原文。这是一份用于导出测试的资料。"
    committed = await _upload(client, workspace_id, body.encode(), "source.md")
    asset_id = committed["asset"]["id"]
    await _drain(workspace_id)

    async with privileged_worker_session() as session:
        item_id = await session.scalar(
            text(
                "insert into knowledge_items "
                "(workspace_id, asset_id, kind, body, evidence_quote, library, "
                " granularity, origin, source_grade, confidence) "
                "values (:ws, :asset, 'KNOWLEDGE', :body, :quote, 'INBOX', "
                "        'ATOM', 'UPLOAD', 'PRIMARY', 0.9) returning id"
            ),
            {"ws": workspace_id, "asset": asset_id, "body": body, "quote": body},
        )
        topic_id = await session.scalar(
            text(
                "insert into topics (workspace_id, title, status) "
                "values (:ws, '导出选题', 'CANDIDATE') returning id"
            ),
            {"ws": workspace_id},
        )
        await session.execute(
            text(
                "insert into topic_knowledge "
                "(workspace_id, topic_id, item_id, relation, state) "
                "values (:ws, :topic, :item, 'SUPPORTS', 'CONFIRMED')"
            ),
            {"ws": workspace_id, "topic": topic_id, "item": item_id},
        )
        await session.commit()

    response = await client.get(f"{API}/workspaces/{workspace_id}/assets/export")
    assert response.status_code == 200, response.text

    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = archive.namelist()
    assert any(name.startswith("atoms/") for name in names)
    assert "knowledge/meta.json" in names
    assert any(name.startswith("knowledge/files/") for name in names)

    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["format"] == "xing.export.v2"
    assert manifest["atom_count"] >= 1
    assert manifest["knowledge_asset_count"] >= 1

    atom_name = next(name for name in names if name.startswith("atoms/"))
    atom_text = archive.read(atom_name).decode("utf-8")
    assert "library: INBOX" in atom_text
    assert "origin: UPLOAD" in atom_text
    assert body in atom_text

    relations = json.loads(archive.read("relations.json"))
    assert relations["format"] == "xing.relations.v2"
    assert relations["atom_relations"][0]["to"] == str(topic_id)
    assert relations["atom_relations"][0]["relation"] == "SUPPORTS"
