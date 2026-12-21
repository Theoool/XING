"""P3：run 级工作记忆与 gaps 回填。

四件事：

1. GAP 去重，不把同一句「没命中」写成十二条待办；
2. 人写的 INSTRUCTION / REJECTED 能落库并被读取；
3. ``interrupt`` 落成 pinned INSTRUCTION；
4. 工具返回的 gaps 会由 orchestrator 自动写进 run_notes。
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from xing.core.config import settings
from xing.db.worker import WorkerSession
from xing.db.worker import dispose as dispose_worker
from xing.models.runtime import AgentRun
from xing.services import agent_notes_service as run_notes

API = "/api/v1"


@pytest.fixture(autouse=True)
async def _dispose_worker_engine():
    yield
    await dispose_worker()


@pytest.fixture
async def session() -> AsyncSession:
    async with WorkerSession() as instance:
        yield instance


@pytest.fixture
async def workspace(client: AsyncClient):
    response = await client.post(f"{API}/workspaces", json={"name": f"notes-{uuid4()}"})
    assert response.status_code == 201, response.text
    created = response.json()
    yield created

    admin = create_async_engine(settings.migration_database_url, poolclass=NullPool)
    async with admin.begin() as conn:
        # tool_calls.run_id 是 RESTRICT，先清审计；notes 随 agent_runs 级联。
        await conn.execute(
            text("delete from tool_calls where workspace_id = :id"), {"id": created["id"]}
        )
        await conn.execute(
            text("delete from workspaces where id = :id"), {"id": created["id"]}
        )
    await admin.dispose()


async def _seed_run(session: AsyncSession, workspace_id: str) -> UUID:
    run = AgentRun(
        workspace_id=UUID(workspace_id),
        agent_name="orchestrator",
        goal="测试 run 工作记忆",
    )
    session.add(run)
    await session.commit()
    return run.id


async def test_gap_note_is_deduped(session: AsyncSession, workspace: dict) -> None:
    run_id = await _seed_run(session, workspace["id"])
    for _ in range(3):
        await run_notes.add_note(
            session,
            workspace_id=UUID(workspace["id"]),
            run_id=run_id,
            kind="GAP",
            content="knowledge.search: 知识库没有命中",
        )

    notes = await run_notes.list_notes(
        session, workspace_id=UUID(workspace["id"]), run_id=run_id
    )
    assert len(notes) == 1
    assert notes[0].kind == "GAP"
    assert "[GAP]" in run_notes.render_notes(notes)


async def test_api_writes_rejected_and_interrupt_instruction(
    client: AsyncClient, session: AsyncSession, workspace: dict
) -> None:
    workspace_id = workspace["id"]
    run_id = await _seed_run(session, workspace_id)

    rejected = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/runs/{run_id}/notes",
        json={"kind": "REJECTED", "content": "不要写观点型，要案例型"},
    )
    assert rejected.status_code == 201, rejected.text
    assert rejected.json()["kind"] == "REJECTED"

    interrupted = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/runs/{run_id}/interrupt",
        json={"instruction": "换一个更实操的角度"},
    )
    assert interrupted.status_code == 201, interrupted.text
    assert interrupted.json()["kind"] == "INSTRUCTION"
    assert interrupted.json()["pinned"] is True

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/agent/runs/{run_id}/notes"
    )
    assert listed.status_code == 200, listed.text
    kinds = {note["kind"] for note in listed.json()}
    assert kinds == {"REJECTED", "INSTRUCTION"}


async def test_orchestrator_persists_tool_gaps(
    client: AsyncClient, workspace: dict
) -> None:
    """stub 链路查一个空库，三个检索工具都会返回 gap，orchestrator 应落库。"""
    workspace_id = workspace["id"]
    conversation = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations", json={}
    )
    assert conversation.status_code == 201, conversation.text
    conversation_id = conversation.json()["id"]

    sent = await client.post(
        f"{API}/workspaces/{workspace_id}/agent/conversations/{conversation_id}/messages",
        json={"content": "查一下完全不存在的知识库素材", "mode": "read"},
    )
    assert sent.status_code == 200, sent.text
    run_id = sent.json()["run_id"]
    assert run_id

    listed = await client.get(
        f"{API}/workspaces/{workspace_id}/agent/runs/{run_id}/notes"
    )
    assert listed.status_code == 200, listed.text
    gaps = [note for note in listed.json() if note["kind"] == "GAP"]
    assert gaps, "工具返回了 gaps，但 orchestrator 没有落成 run_notes"
    assert any("知识库没有命中" in note["content"] for note in gaps)
