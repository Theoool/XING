"""P4：导入资料抽原子。

两个边界：

- 短文档整篇一条 DOCUMENT，不调模型；
- 长文档保留 DOCUMENT，再抽 ATOM；每条 quote 必须能在原文定位。
"""

from __future__ import annotations

from uuid import uuid4

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from tests._chat_stub import patch_graph_model
from xing.core.config import settings
from xing.db.worker import dispose as dispose_worker
from xing.db.worker import privileged_worker_session
from xing.knowledge.extractor import Atom, AtomBatch
from xing.worker import queue, runner

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"atoms-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": created["id"]}
        )
    await admin.dispose()


def _long_body() -> tuple[str, list[str]]:
    paragraphs = [
        f"第{i}段：这个行业的关键变量是交付速度，而不是宣传口号。细节{i}。" * 30
        for i in range(1, 9)
    ]
    return "\n\n".join(paragraphs), paragraphs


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


async def _drain(workspace_id: str, max_tasks: int = 20) -> None:
    for _ in range(max_tasks):
        async with privileged_worker_session() as session:
            task = await queue.claim_one(
                session, worker_id="atoms-test", workspace_id=workspace_id
            )
            await session.commit()
        if task is None:
            return
        outcome = await runner.run_task(task.id, worker_id="atoms-test")
        assert outcome.status in {"SUCCEEDED", "SKIPPED"}, outcome


async def test_long_import_creates_atoms_that_quote_the_source(
    client: AsyncClient, workspace: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace_id = workspace["id"]
    body, paragraphs = _long_body()

    def responder(_request: object) -> AtomBatch:
        return AtomBatch(
            atoms=[
                Atom(kind="KNOWLEDGE", statement=f"判断{i}", quote=paragraph[:60])
                for i, paragraph in enumerate(paragraphs)
            ]
        )

    patch_graph_model(monkeypatch, responder)
    await _upload(client, workspace_id, body.encode(), "report.md")
    await _drain(workspace_id)

    async with privileged_worker_session() as session:
        rows = (
            await session.execute(
                text(
                    "select granularity, body, evidence_quote, asset_id "
                    "from knowledge_items where workspace_id = :ws "
                    "and asset_id is not null order by granularity, created_at"
                ),
                {"ws": workspace_id},
            )
        ).all()

    documents = [row for row in rows if row.granularity == "DOCUMENT"]
    atoms = [row for row in rows if row.granularity == "ATOM"]
    assert len(documents) == 1
    assert len(atoms) == 8
    document_body = documents[0].body
    for atom in atoms:
        assert atom.evidence_quote
        assert atom.evidence_quote.replace(" ", "") in document_body.replace(" ", "")


async def test_short_import_stays_a_single_document(
    client: AsyncClient, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    body = "短资料：只有一条判断，不拆原子。"
    await _upload(client, workspace_id, body.encode(), "short.md")
    await _drain(workspace_id)

    async with privileged_worker_session() as session:
        rows = (
            await session.execute(
                text(
                    "select granularity from knowledge_items "
                    "where workspace_id = :ws and asset_id is not null"
                ),
                {"ws": workspace_id},
            )
        ).all()

    assert [row.granularity for row in rows] == ["DOCUMENT"]
